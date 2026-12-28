"""E2.13 fixture: 90 synthetic notes (50 in 10 planted-conflict groups, 40 consistent, near-miss
traps among them). `uv run python scripts/stn_fixture.py` rewrites tests/fixtures/dates_stn.jsonl.
Row: {id, group, body, planted}; planted = true for the notes that make the group's conflict."""

from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "dates_stn.jsonl"

# (group, [(body, planted)]): five notes each; 2-3 are the conflict, the rest agree with the truth
CONFLICTS = {
    "c01": [  # absolute vs absolute, same event
        ("The midterm is on 2026-03-10.", 1),
        ("Midterm schedule: the midterm is on 12 March 2026.", 1),
        ("Bring a calculator to the midterm. Room 4B.", 0),
        ("The midterm is on 10 March 2026, said the syllabus.", 0),
        ("Revision for the midterm starts early.", 0),
    ],
    "c02": [  # absolute vs relative, 3 notes
        ("Lab report is on 2026-04-01.", 1),
        ("Viva is 2 weeks after lab report.", 1),
        ("Viva is on 2026-04-20.", 1),
        ("The lab report is on 1 April 2026 per the portal.", 0),
        ("Prepare slides for the viva.", 0),
    ],
    "c03": [  # chain of relative offsets against an absolute
        ("Project demo is 3 days before the final review.", 1),
        ("Final review is 1 week before the board meeting.", 1),
        ("Board meeting is on 2026-05-10. Project demo is on 2026-05-08.", 1),
        ("Board meeting is on 10 May 2026 in the main hall.", 0),
        ("Final review is on 2026-05-03.", 0),
    ],
    "c04": [  # pure ordering cycle
        ("Essay is before the finals.", 1),
        ("Finals is before the oral.", 1),
        ("Oral is before the essay.", 1),
        ("Essay is on 2026-02-01.", 0),
        ("Finals is on 2026-02-10.", 0),
    ],
    "c05": [  # ordering against a date
        ("Quiz is after the chemistry test.", 1),
        ("Chemistry test is on 2026-06-10.", 1),
        ("Quiz is on 2026-06-05.", 1),
        ("The chemistry test is on 10 June 2026, hall 2.", 0),
        ("Study group meets before the chemistry test.", 0),
    ],
    "c06": [  # Hindi absolute vs absolute
        ("परीक्षा 5 मार्च 2026", 1),
        ("परीक्षा 7 मार्च 2026", 1),
        ("परीक्षा 5 मार्च 2026 को होगी", 0),
        ("पुस्तकालय में तैयारी करें", 0),
        ("परीक्षा की सूची आज आई", 0),
    ],
    "c07": [  # Malayalam absolute vs absolute
        ("പരീക്ഷ 5 മാർച്ച് 2026", 1),
        ("പരീക്ഷ 9 മാർച്ച് 2026", 1),
        ("പരീക്ഷ 5 മാർച്ച് 2026", 0),
        ("ക്ലാസ് രാവിലെ ആണ്", 0),
        ("പരീക്ഷ ഹാൾ ടിക്കറ്റ് എടുക്കുക", 0),
    ],
    "c08": [  # same-day vs two dates
        ("Workshop is the same day as the seminar.", 1),
        ("Seminar is on 2026-07-14.", 1),
        ("Workshop is on 2026-07-16.", 1),
        ("The seminar is on 14 July 2026.", 0),
        ("Seminar room is on floor 3.", 0),
    ],
    "c09": [  # months interval too short
        ("Revision camp is 2 months after the entrance test.", 1),
        ("Entrance test is on 2026-01-10.", 1),
        ("Revision camp is on 2026-06-01.", 1),
        ("The entrance test is on 10 January 2026.", 0),
        ("Camp packing list ready.", 0),
    ],
    "c10": [  # relative to a stated anchor vs absolute
        ("Written on 2026-02-02. Submission is tomorrow.", 1),
        ("Submission is on 2026-02-09.", 1),
        ("The submission is on 2026-02-03 per the portal.", 0),
        ("Reminder: format the references.", 0),
        ("Written on 2026-02-01. Draft is 2 days before the submission.", 0),
    ],
}

# 40 consistent notes: (body); several are deliberate near-miss traps
CONSISTENT = [
    # same event, same day, different forms
    "The guest talk is on 2026-08-04.",
    "Guest talk: the guest talk is on 4 August 2026.",
    "The thesis defence is on 2026-09-01. The thesis defence is on September 1, 2026.",
    "Quiz one is on 2026-03-03.",
    "Quiz one is on 3 March 2026 in room 5.",
    # two different events on one day
    "Chemistry lab is on 2026-10-05.",
    "Physics lab is on 2026-10-05.",
    # satisfiable relative chains
    "Poster is 1 week before the symposium.",
    "Symposium is on 2026-11-20.",
    "Poster is on 2026-11-13.",
    "Rehearsal is 2 days before the poster.",
    "Rehearsal is on 2026-11-11.",
    # satisfiable ordering
    "Alpha draft is before the alpha review.",
    "Alpha review is before the alpha release.",
    "Alpha draft is on 2026-01-05. Alpha release is on 2026-01-30.",
    # months, inside the 28..31 per month range
    "Follow-up is 1 month after the clinic visit.",
    "Clinic visit is on 2026-04-02.",
    "Follow-up is on 2026-05-02.",
    # ambiguous bare weekdays, no anchor: no constraint
    "Standup is on Friday.",
    "Standup is on Monday.",
    "The sprint review is next Friday.",
    "The sprint review is on 2026-05-22.",
    # next Friday with a stated anchor (2026-03-02 is a Monday)
    "Written on 2026-03-02. Demo is next Friday.",
    "Demo is on 2026-03-06.",
    "Written on 2026-03-02. Retro is tomorrow.",
    "Retro is on 2026-03-03.",
    # year-less dates: not read
    "Open day is on 12 Nov.",
    "Open day is on 14 Nov.",
    # a weekday beside a full date: the parser reads the weekday, the note is ignored
    "Quiz two is on Friday 2026-03-06.",
    "Quiz two is on 2026-03-06.",
    # Hindi and Malayalam duplicates
    "प्रवेश परीक्षा 12 अप्रैल 2026",
    "प्रवेश परीक्षा 12 अप्रैल 2026 को होगी",
    "പ്രവേശന പരീക്ഷ 12 ഏപ്രിൽ 2026",
    "പ്രവേശന പരീക്ഷ 12 ഏപ്രിൽ 2026",
    # shared words, different events
    "Exam one is on 2026-06-01.",
    "Exam two is on 2026-06-15.",
    # plain notes with no dates
    "Remember to drink water and sleep early.",
    "The library closes at 9 pm.",
    "Bought notebook for 40 rupees.",
    "Recipe notes: use two cups of rice.",
]


def rows() -> list[dict]:
    out = []
    for g, notes in CONFLICTS.items():
        for i, (body, planted) in enumerate(notes, 1):
            out.append({"id": f"{g}-{i}", "group": g, "body": body, "planted": bool(planted)})
    for i, body in enumerate(CONSISTENT, 1):
        out.append({"id": f"ok-{i:02d}", "group": f"ok-{i:02d}", "body": body, "planted": False})
    return out


if __name__ == "__main__":
    data = rows()
    OUT.write_bytes("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in data).encode("utf-8"))
    print(len(data), "notes")
