"""Writes tests/fixtures/contra/machine_lines.json: the fixture of the X5.5 fix (CONTRAFIX).

`true`: 15 real contradictions the owner wrote (number and date changes; two are between journal
days, one a look-alike of a machine tally, two with a row label). Each must flag.
`machine`: pairs of lines the app or an AI app wrote (browse tallies, session counters,
safety-net and saved-chat lines, AI progress logs) that differ in a number the way a growing
tally does. None may flag. All names are invented; no owner text.

Run: uv run python tests/fixtures/contra/gen_machine.py
"""

import json
from datetime import date, timedelta
from pathlib import Path


def note(id, body, folder="notes", ai=False, front=""):
    return {"folder": folder, "id": id, "body": body, "ai": ai, "front": front}


def day(id, hhmm, text, ai=False):
    return note(id, f"## Log\n- {hhmm} {text}", "journal", ai)


TRUE = [
    (
        "n1",
        "number",
        note("t-n1a", "Meera paid 450 rupees for the Kindle Scribe."),
        note("t-n1b", "Meera paid 500 rupees for the Kindle Scribe."),
    ),
    (
        "n2",
        "number",
        note("t-n2a", "The Orbit Labs hackathon has 40 teams registered."),
        note("t-n2b", "The Orbit Labs hackathon has 55 teams registered."),
    ),
    (
        "n3",
        "number",
        note("t-n3a", "My Rust course at Udemy costs 499 rupees."),
        note("t-n3b", "My Rust course at Udemy costs 799 rupees."),
    ),
    (
        "n4",
        "number",
        note("t-n4a", "Tarun scored 82 marks in the Algebra midterm."),
        note("t-n4b", "Tarun scored 91 marks in the Algebra midterm."),
    ),
    (
        "n5",
        "number",
        note("t-n5a", "I spent 5 hours on Rust this week."),
        note("t-n5b", "I spent 8 hours on Rust this week."),
    ),
    (
        "n6",
        "number",
        note("t-n6a", "The Kochi hostel room has 4 beds."),
        note("t-n6b", "The Kochi hostel room has 6 beds."),
    ),
    (
        "n7",
        "number",
        day("2026-10-15", "09:10", "Practice at Beacon Gym costs 1200 rupees a month."),
        day("2026-10-22", "09:10", "Practice at Beacon Gym costs 1500 rupees a month."),
    ),
    (
        "d1",
        "date",
        note("t-d1a", "The Acme Corp exam is on 12 March 2027."),
        note("t-d1b", "The Acme Corp exam is on 14 March 2027."),
    ),
    (
        "d2",
        "date",
        note("t-d2a", "Rahul's flight to Pune leaves on 3 January 2027."),
        note("t-d2b", "Rahul's flight to Pune leaves on 5 January 2027."),
    ),
    (
        "d3",
        "date",
        note("t-d3a", "The Orbit Labs demo day is on 20 February 2027."),
        note("t-d3b", "The Orbit Labs demo day is on 27 February 2027."),
    ),
    (
        "d4",
        "date",
        note("t-d4a", "Neha submitted the Lumen thesis on 2026-11-02."),
        note("t-d4b", "Neha submitted the Lumen thesis on 2026-11-09."),
    ),
    (
        "d5",
        "date",
        day("2026-10-16", "10:00", "The Cedar Valley interview is on 8 April 2027."),
        day("2026-10-23", "10:00", "The Cedar Valley interview is on 15 April 2027."),
    ),
    (
        "d6",
        "date",
        note("t-d6a", "The Kestrel visa appointment is on 9 June 2027."),
        note("t-d6b", "The Kestrel visa appointment is on 16 June 2027."),
    ),
]


def brow(secs, title, days):
    return f"Browsing: spent {secs} on {title} this week ({days} days)"


_D = iter((date(2026, 11, 1) + timedelta(d)).isoformat() for d in range(80))
MACHINE = []  # (id, kind, page a, page b)
for i, (t, a, b) in enumerate(
    [
        ("Rust", "12 min", "47 min"),
        ("Python", "3 min", "1 h 5 min"),
        ("Kubernetes", "6 min", "20 min"),
        ("Docker", "2 min", "9 min"),
        ("Figma", "30 min", "1 h 10 min"),
        ("Linear Algebra", "5 min", "18 min"),
        ("Postgres", "9 min", "33 min"),
        ("Go", "1 min", "7 min"),
    ]
):
    MACHINE.append(
        (
            f"m-brow{i}",
            "browse tally",
            day(next(_D), "10:00", brow(a, t, 3)),
            day(next(_D), "11:00", brow(b, t, 5)),
        )
    )
for i, (ma, ca, ga, cb, gb) in enumerate(
    [
        ("ambient", 1, 0, 9, 0),
        ("ambient", 2, 0, 3, 2),
        ("study", 4, 3, 12, 8),
        ("ambient", 0, 0, 6, 0),
    ]
):
    MACHINE.append(
        (
            f"m-sess{i}",
            "session counter",
            day(next(_D), "18:00", f"session {ma}: {ca} changes, {ga} graded"),
            day(next(_D), "19:00", f"session {ma}: {cb} changes, {gb} graded"),
        )
    )
for i, (a, b) in enumerate(
    [
        (
            "from 2 chats, 1 new concept, 1 taught, 3 touches",
            "from 5 chats, 4 new concepts, 2 taught, 9 touches",
        ),
        (
            "from 1 chat, 0 new concepts, 1 taught, 2 touches",
            "from 3 chats, 2 new concepts, 0 taught, 6 touches",
        ),
        (
            "from 4 chats, 3 new concepts, 3 taught, 8 touches",
            "from 6 chats, 1 new concept, 5 taught, 2 touches",
        ),
    ]
):
    MACHINE.append(
        (
            f"m-net{i}",
            "safety-net counter",
            day(next(_D), "07:00", f"Safety net: {a}"),
            day(next(_D), "08:00", f"Safety net: {b}"),
        )
    )
for i, (t, a, b) in enumerate([("Resume review", 5, 8), ("Interview prep", 2, 11)]):
    MACHINE.append(
        (
            f"m-chat{i}",
            "saved-chat line",
            day(next(_D), "12:00", f"Saved chat: {t} ({a} pages)"),
            day(next(_D), "13:00", f"Saved chat: {t} ({b} pages)"),
        )
    )
for i, (a, b) in enumerate(
    [
        (
            "Window 14 (8 Dec, 05:01 IST). The 4 night-run core failures were triaged.",
            "Window 15 (9 Dec, 05:01 IST). The 6 night-run core failures were triaged.",
        ),
        (
            "Keepfold: pushed 3 fixes to the Orbit Labs sync, 12 tests green.",
            "Keepfold: pushed 5 fixes to the Orbit Labs sync, 19 tests green.",
        ),
    ]
):
    MACHINE.append(
        (
            f"m-ai{i}",
            "AI progress log",
            day(next(_D), "05:00", a, ai=True),
            day(next(_D), "05:30", b, ai=True),
        )
    )
for i, (t, a) in enumerate(
    [
        ("I spent 2 hours on Rust this week.", "Browsing: spent 12 min on Rust this week (3 days)"),
        (
            "I spent 40 minutes on Python this week.",
            "Browsing: spent 3 h on Python this week (5 days)",
        ),
        (
            "Docker took 90 minutes of my week.",
            "Browsing: spent 9 min on Docker this week (3 days)",
        ),
    ]
):
    MACHINE.append(
        (f"m-mix{i}", "note against a tally", note(f"m-mix{i}-note", t), day(next(_D), "14:00", a))
    )

# Added after the first run on the owner's vault copy (not frozen before it): the other shapes
# that run showed, as the app writes them: topic hub pages, a month page's Links rows, a quoted
# prompt in the owner's chat turn, and citations cut in two by the sentence splitter.
HUB = 'kind: "note"\nnote_type: "structure"\ntags: ["topic"]\n'


def hub(id, line):
    return note(id, f"# {id}\n\n{line}", front=HUB)


def chat(id, turn):
    head = "Timeline: [[2026-12-01]] \u00b7 Source: Claude Code \u00b7 Date: 2026-12-05"
    head += " \u00b7 My turns only"
    return note(id, f"# {id}\n\n{head}\n\n**Me:** {turn}", "resources")


PART = "Part of [[topic-{0}|{1}]] \u00b7 first explored {2} \u00b7 last {3} \u00b7 {4}"
for i, (a, b) in enumerate(
    [
        (
            ("x", "Software", "2025-09-13", "2026-11-11", "Perplexity 14, Gemini 3"),
            ("x", "Software", "2025-09-08", "2026-11-01", "Perplexity 7, Gemini 4"),
        ),
        (
            ("y", "GIS", "2026-04-14", "2026-04-27", "Gemini 87"),
            ("y", "GIS", "2026-04-14", "2026-04-27", "Gemini 15"),
        ),
        (
            ("z", "Design", "2025-11-19", "2026-07-25", "Perplexity 8, Gemini 3"),
            ("z", "Design", "2025-09-04", "2026-07-27", "Perplexity 14, Gemini 6"),
        ),
        (
            ("w", "Food", "2023-07-01", "2023-07-30", "Gemini 5"),
            ("w", "Food", "2023-06-01", "2023-06-30", "Gemini 1"),
        ),
        (
            ("v", "Cars", "2026-06-02", "2026-06-09", "Perplexity 4"),
            ("v", "Cars", "2026-06-02", "2026-06-21", "Perplexity 9"),
        ),
    ]
):
    MACHINE.append(
        (
            f"m-hub{i}",
            "topic hub line",
            hub(f"topic-h{i}a", PART.format(*a)),
            hub(f"topic-h{i}b", PART.format(*b)),
        )
    )
MACHINE.append(
    (
        "m-hub5",
        "topic hub line",
        hub("topic-h5a", "[2026-06] YouTube: 11 watched, e.g. a plain Rust video"),
        hub("topic-h5b", "[2026-06] YouTube: 18 watched, e.g. a plain Rust video"),
    )
)
for i, (t, a, b) in enumerate(
    [
        ("topic-finance-futures", 5, 13),
        ("topic-finance-options", 6, 13),
        ("topic-maths-mgf", 6, 25),
        ("topic-law-torts", 2, 9),
    ]
):
    MACHINE.append(
        (
            f"m-link{i}",
            "month Links row",
            note(f"2026-{i + 1:02d}-01", f"## Links\n- [[{t}|Topic {i}]] ({a})", "journal"),
            note(f"2027-{i + 1:02d}-01", f"## Links\n- [[{t}|Topic {i}]] ({b})", "journal"),
        )
    )
for i, (a, b) in enumerate(
    [
        (
            '"Window reset (07:00 IST, 5 Dec). Check usage and keep this window under 95%.',
            '"Window reset (05:00 IST, 8 Dec). Check usage and keep this window under 95%.',
        ),
        (
            "\u201cWindow reset (06:00 IST, 9 Dec). Review the 3 finished agents first.",
            "\u201cWindow reset (06:00 IST, 12 Dec). Review the 7 finished agents first.",
        ),
        (
            '"Resume the Orbit Labs sync work (12 tests) and report.',
            '"Resume the Orbit Labs sync work (19 tests) and report.',
        ),
    ]
):
    MACHINE.append((f"m-quote{i}", "quoted prompt", chat(f"chat-q{i}a", a), chat(f"chat-q{i}b", b)))
for i, (a, b) in enumerate(
    [
        (
            "Journal of Financial Economics, 37(1), pp. 12-15.",
            "Journal of Financial Economics, 79(3), pp. 40-52.",
        ),
        (
            "Annals of Statistics, 12(2), vol. 4 of the Orbit series.",
            "Annals of Statistics, 15(6), vol. 4 of the Orbit series.",
        ),
        (
            "The Lumen model first appeared in Orbit Labs Review, 8(2), cf. 2019.",
            "The Lumen model first appeared in Orbit Labs Review, 11(4), cf. 2019.",
        ),
    ]
):
    MACHINE.append((f"m-cite{i}", "cut citation", chat(f"chat-c{i}a", a), chat(f"chat-c{i}b", b)))

# Added after the first full run on the vault copy, which showed one more shape: rows of a plan or
# a list, whose leading label (Day 14, LC 990, a date) names the record, so two rows that differ
# in it are two records; a pasted markup tag opening a chat turn is the same kind of line.
for i, (a, b) in enumerate(
    [
        (
            "Day 14 stretch; hard stretch moved to buffer (6 Nov).",
            "Day 16 stretch; hard stretch moved to buffer (6 Nov).",
        ),
        ("Day 6 P3 (Python).", "Day 8 P3 (Python)."),
        ("Day 15 variety extra.", "Day 8 variety extra."),
        ("Day 16 SQL core (new, 8 Nov).", "Day 17 SQL core (new, 8 Nov)."),
        ("Day 3 P4 (C++).", "Day 2 P4 (C++)."),
        ("LC 990 on 22 Oct 2026.", "LC 180 on 18 Oct 2026."),
    ]
):
    MACHINE.append(
        (f"m-row{i}", "plan row", note(f"lc-{i}a", a, "problems"), note(f"lc-{i}b", b, "problems"))
    )
for i, (a, b) in enumerate(
    [
        ("2025-01-10 6 Kids Vs 2 Secret Adults", "2025-01-11 6 Kids Vs 2 Secret Adults"),
        ("2026-03-02 Orbit Labs keynote, Neha Rao", "2026-03-09 Orbit Labs keynote, Neha Rao"),
    ]
):
    MACHINE.append(
        (
            f"m-dated{i}",
            "dated list row",
            note(f"yt-{i}a", a, "resources"),
            note(f"yt-{i}b", b, "resources"),
        )
    )
MACHINE.append(
    (
        "m-tag",
        "markup tag",
        chat("chat-t0a", '<scheduled-task name="resume-0635" file="SKILL-1.md">'),
        chat("chat-t0b", '<scheduled-task name="resume-0705" file="SKILL-2.md">'),
    )
)
TRUE += [
    (
        "n8",
        "number",
        note("t-n8a", "Week 3 homework has 5 questions."),
        note("t-n8b", "Week 3 homework has 7 questions."),
    ),
    (
        "d7",
        "date",
        note("t-d7a", "Week 3 homework is due on 12 March 2027."),
        note("t-d7b", "Week 3 homework is due on 14 March 2027."),
    ),
]


def main():
    out = {
        "true": [{"id": i, "rule": r, "pages": [a, b]} for i, r, a, b in TRUE],
        "machine": [{"id": i, "kind": k, "pages": [a, b]} for i, k, a, b in MACHINE],
    }
    p = Path(__file__).with_name("machine_lines.json")
    p.write_text(
        json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
    lines = sum(len(c["pages"]) for c in out["machine"])
    print(f"{len(out['true'])} true pairs, {len(out['machine'])} machine pairs ({lines} lines)")


if __name__ == "__main__":
    main()
