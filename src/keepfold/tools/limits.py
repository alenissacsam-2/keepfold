"""Every tunable number and fixed set the tools read: caps, kinds, field lists and patterns."""

from __future__ import annotations

import re
from typing import Literal

from keepfold import levels
from keepfold import session as session_mod

QUIZ_MAX = 20
WHY_MAX = 200
QUESTION_MAX = 500  # a self_report's `question`
STUCK_TITLE = 60  # the title of the mistake a `stuck` log opens
SYLLABUS_MAX = 60  # lessons one keepfold_add of a track takes in its `syllabus`

# Note formats: the frontmatter keepfold_add accepts per note kind
ADD_FIELDS = {
    "problem": {"url", "platform", "difficulty", "concepts", "status", "solved_on", "summary"},
    "assessment": {
        "company",
        "kind",
        "date",
        "outcome",
        "score",
        "application",
        "tests",
        "tested_concepts",
        "summary",
        "concepts",
        "course",
    },
    "application": {
        "company",
        "role",
        "status",
        "applied_on",
        "ctc",
        "assessments",
        "assessment",
        "summary",
        "min_cgpa",
        "branches",
        "max_backlogs",
    },  # planner.RULE_FIELDS
    "mistake": {"concepts", "summary"},
    # wiki kinds; not catalog kinds, never in the FSRS queue
    "resource": {
        "resource_type",
        "url",
        "source",
        "status",
        "covers",
        "summary",
        "related",
        "private",
        "series",
    },
    "note": {"note_type", "tags", "summary", "related", "private", "scope", "maturity", "series"},
    "project": {
        "status",
        "repo_url",
        "stack",
        "applies",
        "decisions",
        "summary",
        "related",
        "private",
    },
    "decision": {
        "date",
        "status",
        "project",
        "summary",
        "related",
        "private",
        "review_on",
        "options",
        "chosen",
        "cues",
    },
    # open loops; never in levels or the planner
    "loop": {
        "loop_type",
        "status",
        "due",
        "date",
        "related",
        "summary",
        "private",
        "trigger",
        "blocker",
        "expires",
        "evidence",
        "cues",
        "remind_at",
    },  # cues: a pending intention's; remind_at: a local time the app reminds
    # a study plan or sprint: steps are `- [ ] ` lines under ## Steps (planner.plans)
    "track": {
        "subject",
        "deadline",
        "status",
        "summary",
        "path",
        "credits",
        "grade",
        "classes_held",
        "classes_attended",
    },  # the last four: planner.coursework.COURSE_FIELDS
}

# Durable statements whose relative dates are pinned on write (dates.pin): keepfold_add's
# title and summary, keepfold_patch's appended or revised lines, journal lines
PIN_KINDS = frozenset({"me", "note", "decision", "loop", "journal"})

# the non-optional fields of a wiki page, written on every new one
WIKI_DEFAULTS = {
    "resource": {"resource_type": "other", "status": "queued", "covers": [], "related": []},
    "note": {"tags": [], "related": []},
    "project": {"status": "idea", "stack": [], "applies": [], "decisions": [], "related": []},
    "decision": {"status": "proposed", "related": []},
    "loop": {"loop_type": "commitment", "status": "open", "related": []},
}

LINK_FIELDS = ("related", "covers", "applies", "decisions")
DECISION_BODY = (
    "\n\n## Context\n\n## Options\n\n## Decision\n\n## Consequences\n\n## Outcome\n\n## Lesson\n"
)

RAW_TEXT_SUFFIXES = (".md", ".txt")
ASSESSMENT_KINDS = {"oa", "mock", "interview", "test"}
VERDICTS = ("correct", "partial", "wrong")

# me/ pages that steer study sessions, and the modes where editing them is expected
WATCHED_PAGES = {"teaching-contract": "contract", "profile": "profile"}

ASK_TRAPS = 2  # linked mistake notes an ask names: a stale note re-tests a fixed weakness

# A long or two-part question tests several things, so a miss cannot name the gap
ASK_LONG = 280

# Keepfold_log kinds that write files, not keyed events; their key goes on a `keyed` marker
FILE_LOG_KINDS = frozenset({"journal", "capture", "voice_sample"})

SPLITS_MAX = 2  # split proposals per keepfold_reflect, to bound CPU
CHECK_SENTENCES, CHECK_CHARS = 20, 4000  # one recall per sentence
CHECK_MIN = 0.5  # a weaker or keyword-only hit ("I like hiking" -> SQL LIKE) is no claim
EVIDENCE = 3  # the top recall hits that carry `at` and their best passage

# Prime's coverage line: at most this many sources, most pages first, then "+N more"
COVERAGE_MAX = 3

COVERAGE_KINDS = ("note", "resource", "decision", "project", "loop", "journal", "browse")
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+|\n+")
CONTEXT_CAPS = {
    "profile": 400,
    "topic": 700,
    "projects": 500,
    "related": 500,
    "personality": 400,
    "goals": 200,
    "gaps": 350,
}  # preferences get the rest

# keepfold_prime's Related part; the light blocks and PRIME_MAX, PRIME_CAPS are in keepfold.prime
PRIME_POOL, PRIME_RECALLS, PRIME_MISTAKES = 8, 3, 2

READ_SIMILAR = 3  # meaning-neighbours keepfold_read lists, from head vectors in memory

# Pages changed or touched in the last LATELY_DAYS, a hint at what the user is up to
PRIME_LATELY, LATELY_DAYS = 3, 7

# the live chat log (Engine._chat_log): a call this long after the last one starts a new chat,
# and the length of a gist
CHAT_IDLE, GIST_CHARS = 2 * 3600, 300

TOUCH_MAX = 5
HARVEST_CAP, HARVEST_WAIT = 4, 12  # a session's waiting about-me proposals; all waiting lines
HARVEST_NO_LOG = frozenset(levels.EVIDENCE_LOG_KINDS) | {
    "assessment_result",
    "spot_check",
    "stuck",
    "unsure",
}  # evidence kinds, and the confusion and unsure records, which a harvest has no student to make

HUB_GENERATED = (
    "## Sub-topics",
    "## Subtopics",
    "## Areas",
    "## Conversations",
    "## Other conversations",
    "## Watched & searched",
)  # topics.build's own

EXTERNAL_SOURCE = re.compile(r"^(https?://|raw/)", re.IGNORECASE)  # a body from outside
SCOPE_HEADINGS = {
    "coding": "Coding",
    "communication": "Communication",
    "learning": "Learning",
    "projects": "Projects",
    "environment": "Environment",
    "career": "Career",
    "personal": "Personal",
}

# the contract is served as rules over the model's defaults
CONFIRM_PAGES = (
    "personality",
    "preferences",
    "portrait",
    "voice",
    "teaching-contract",
    "core",
    "setup",
)

STEER_PAGES = ("core", "setup")  # claim pages whose guesses still wait for Approve
# claim pages where an AI app's own MCP call (not Keepfold's harvest, night or import passes,
# which stamp their guesses) waits for Approve: the profile is who the user is
APP_CARD_PAGES = ("profile",)
SAID = 0.6  # the share of a line's content words one logged user turn must hold

# keepfold_patch ops that need `target` (revise, retire and reject: _claim_op; set_topics: none)
PATCH_TARGET = {
    "append_to_section": "the section heading",
    "set_field": "the field name",
    "check_item": "the section heading",
}

SUPERSEDES_MAX = 3  # claim ids one new line may replace
TIDY_FILE = ".keepfold/tidy.json"  # the pair keys Keepfold settled itself, so an undo sticks
GUESS_DAYS = 30  # an AI app's guess this many days old that no app used retires itself

# keepfold_as_me: caps on the task text and the asks
AS_ME_TASK, AS_ME_ASKS = 300, 5

# the server's role, fixed at launch (`keepfold mcp --role`)
ROLES = ("owner", "reader")

READ_TOOLS = frozenset(f"keepfold_{t}" for t in session_mod.READS)

# plan v9 item 8: tools that serve personal text whole (imported chats, writing as the user,
# the self-review pack); refused to a client whose profile lacks the `personal` scope
PERSONAL_TOOLS = ("keepfold_chats", "keepfold_as_me", "keepfold_reflect")

Verdict = Literal["correct", "partial", "wrong"]
ItemType = Literal["recall", "application", "transfer"]

# Keepfold_find(kind="timeline") lists these kinds (and its anchor, of any kind)
TIMELINE_KINDS = ("journal", "note", "resource", "decision", "project", "loop", "concept")

TIMELINE_DAYS, TIMELINE_MAX = 3, 12

# An imported page's `Source: <label>` line near its top (sources.py, chat_import)
SOURCE_LINE = re.compile(r"^(?:Timeline: .*?· )?Source: ([^\n·]+?)[ \t]*(?:·|$)", re.MULTILINE)

MINE = "mine"  # the `source` filter value for pages no import wrote
