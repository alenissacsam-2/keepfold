"""Every tunable number and fixed set the tools read: caps, kinds, field lists and patterns."""

from __future__ import annotations

import re
from typing import Literal

from keepfold import levels
from keepfold import session as session_mod

QUIZ_MAX = 20
WHY_MAX = 200

# SPEC §15a.2 note formats: the frontmatter keepfold_add accepts per note kind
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
    # docs/design/phase4-wiki.md §2: wiki kinds; not catalog kinds, never in the FSRS queue
    "resource": {
        "resource_type",
        "url",
        "source",
        "status",
        "covers",
        "summary",
        "related",
        "private",
    },
    "note": {"note_type", "tags", "summary", "related", "private", "scope"},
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
    },
    # SPEC §0 U7: open loops; never in levels or the planner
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
    },  # R08: a pending intention's cues
    # a study plan or sprint: steps are `- [ ] ` lines under ## Steps (planner.plans)
    "track": {"subject", "deadline", "status", "summary"},
}

# L1: durable statements whose relative dates are pinned on write (dates.pin): keepfold_add's
# title and summary, keepfold_patch's appended or revised lines, journal lines
PIN_KINDS = frozenset({"me", "note", "decision", "loop", "journal"})

# the §2 table's non-optional fields, written on every new wiki page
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

# SEC-1: me/ pages that steer study sessions, and the modes where editing them is expected
WATCHED_PAGES = {"teaching-contract": "contract", "profile": "profile"}

ASK_TRAPS = 2  # linked mistake notes an ask names: a stale note re-tests a fixed weakness

# RR-20: a long or two-part question tests several things, so a miss cannot name the gap
ASK_LONG = 280

# B11: keepfold_log kinds that write files, not keyed events; their key goes on a `keyed` marker
FILE_LOG_KINDS = frozenset({"journal", "capture", "voice_sample"})

SPLITS_MAX = 2  # REVIEW-1005 §6.2: split proposals per keepfold_reflect, to bound CPU
CHECK_SENTENCES, CHECK_CHARS = 20, 4000  # PHASE2.md G1: one recall per sentence
CHECK_MIN = 0.5  # a weaker or keyword-only hit ("I like hiking" -> SQL LIKE) is no claim
EVIDENCE = 3  # RR-12: the top recall hits that carry `at` and their best passage

# RR-5: prime's coverage line: at most this many sources, most pages first, then "+N more"
COVERAGE_MAX = 6

COVERAGE_KINDS = ("note", "resource", "decision", "project", "loop", "journal", "browse")
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+|\n+")
CONTEXT_CAPS = {
    "profile": 400,
    "topic": 700,
    "projects": 500,
    "related": 500,
    "personality": 400,
    "goals": 200,
}  # preferences get the rest

# keepfold_prime's Related part; the light blocks and PRIME_MAX, PRIME_CAPS are in keepfold.prime
PRIME_POOL, PRIME_RECALLS, PRIME_MISTAKES = 8, 3, 2

READ_SIMILAR = 3  # RR-23: meaning-neighbours keepfold_read lists, from head vectors in memory

# RR-21: pages changed or touched in the last LATELY_DAYS, a hint at what the user is up to
PRIME_LATELY, LATELY_DAYS = 3, 7

# the live chat log (Keepfold._chat_log): a call this long after the last one starts a new chat;
# a gist's length; SEEN holds each client's last call, rewritten at most every SEEN_EVERY s
CHAT_IDLE, GIST_CHARS = 2 * 3600, 300

TOUCH_MAX = 5
HARVEST_CAP, HARVEST_WAIT = 4, 12  # a session's waiting about-me proposals; all waiting lines
HARVEST_NO_LOG = frozenset(levels.EVIDENCE_LOG_KINDS) | {
    "assessment_result",
    "spot_check",
}  # evidence kinds

HUB_GENERATED = (
    "## Sub-topics",
    "## Subtopics",
    "## Areas",
    "## Conversations",
    "## Other conversations",
    "## Watched & searched",
)  # topics.build's own

EXTERNAL_SOURCE = re.compile(r"^(https?://|raw/)", re.IGNORECASE)  # v5 F3: a body from outside
SCOPE_HEADINGS = {
    "coding": "Coding",
    "communication": "Communication",
    "learning": "Learning",
    "projects": "Projects",
    "environment": "Environment",
    "career": "Career",
    "personal": "Personal",
}

# SPEC §0 U6, U7; V2; B6: the contract is served as rules over the model's defaults
CONFIRM_PAGES = (
    "personality",
    "preferences",
    "portrait",
    "voice",
    "teaching-contract",
    "core",
    "setup",
)

STEER_PAGES = ("core", "setup")  # D3: claim pages whose guesses still wait for Approve
SAID = 0.6  # R3-2: the share of a line's content words one logged user turn must hold

# keepfold_patch ops that need `target` (revise, retire and reject: _claim_op; set_topics: none)
PATCH_TARGET = {
    "append_to_section": "the section heading",
    "set_field": "the field name",
    "check_item": "the section heading",
}

SUPERSEDES_MAX = 3  # RR-4: claim ids one new line may replace
TIDY_FILE = ".keepfold/tidy.json"  # D1/D2: the pair keys Keepfold settled itself, so an undo sticks
GUESS_DAYS = 30  # G5b-2: an AI app's guess this many days old that no app used retires itself

# PHASE4 V3 keepfold_as_me
AS_ME_TASK, AS_ME_ASKS = 300, 5

# v5 PHASE4 V5: the server's role, fixed at launch (`keepfold mcp --role`)
ROLES = ("owner", "reader")

READ_TOOLS = frozenset(f"keepfold_{t}" for t in session_mod.READS)

# plan v9 item 8: tools that serve personal text whole (imported chats, writing as the user,
# the self-review pack); refused to a client whose profile lacks the `personal` scope
PERSONAL_TOOLS = ("keepfold_chats", "keepfold_as_me", "keepfold_reflect")

Verdict = Literal["correct", "partial", "wrong"]
ItemType = Literal["recall", "application", "transfer"]

# R26: keepfold_find(kind="timeline") lists these kinds (and its anchor, of any kind)
TIMELINE_KINDS = ("journal", "note", "resource", "decision", "project", "loop", "concept")

TIMELINE_DAYS, TIMELINE_MAX = 3, 12

# RR-31: an imported page's `Source: <label>` line near its top (sources.py, chat_import)
SOURCE_LINE = re.compile(r"^(?:Timeline: .*?· )?Source: ([^\n·]+?)[ \t]*(?:·|$)", re.MULTILINE)

MINE = "mine"  # the `source` filter value for pages no import wrote
