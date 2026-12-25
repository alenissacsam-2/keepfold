"""The numbers, names and patterns the topic modules share.

The attach floors and margins (per embedding model), the split limits, and the page and heading
names the generated parts of hub pages use. A number measured on the owner's pages says so."""

from __future__ import annotations

import re

from keepfold.index import STOPWORDS
from keepfold.relink import TOPIC_MAP as ROOT

__all__ = (
    "ROOT",
    "MARGIN",
    "FLOOR",
    "FILING",
    "CODING",
    "CHATS",
    "TOUCH_FLOOR",
    "MIN_MEMBERS",
    "MAX_HUBS",
    "SPLIT_N",
    "MIN_CHILD",
    "MAX_K",
    "MAX_SHARE",
    "SIL_MIN",
    "MAX_DEPTH",
    "RESTARTS",
    "ITERS",
    "LABEL_STOP",
    "PAGE_KINDS",
    "TOPIC_KINDS",
    "CONV",
    "WATCHED",
    "TOP_RE",
    "TL_RE",
    "DAY_RE",
    "MONTH_RE",
)


MARGIN = 0.02  # leave-one-out: 72% of pages attached at 0.93 precision
FLOOR = 0.80  # the top-1 cosine p50 is 0.87, min 0.68
# (floor, margin) per model the head vectors were made with (`filing`); a model not listed
# (a test's fake) gets FLOOR and MARGIN. The LCA rule on the owner's
# backlog: EmbeddingGemma at 0.78/0.03 is ~0.955 path precision (reweighted); 0.80/0.02 is the
# bge-small calibration above. Re-run `keepfold topics eval` when a model is added.
FILING = {
    "BAAI/bge-small-en-v1.5": (FLOOR, MARGIN),
    "onnx-community/embeddinggemma-2-ONNX": (0.78, 0.03),
}
# What a chat is, for the night's file pass and the brain's "Unsorted
# chats" ring alike: a resource whose `Source:` (page_source, lowercased) is a chat_import.LABELS
# app other than a MEMORY_TOOLS one. CODING: chat_import.AGENTS' labels, coding sessions, never
# filed under a topic.
CODING = frozenset({"claude code", "codex", "gemini cli", "copilot cli"})
CHATS = (
    frozenset({"claude", "chatgpt", "gemini", "perplexity", "hermes", "vs code copilot", "cursor"})
    | CODING
)
TOUCH_FLOOR = 0.71  # prime's bare prompt vector to a hub centroid; see arena/touch-final.md
MIN_MEMBERS = 3
MAX_HUBS = 4
SPLIT_N = 25  # spec 3: a hub with more direct pages is a split candidate
MIN_CHILD = 4  # a smaller cluster's members stay on the parent
MAX_K = 8
MAX_SHARE = 0.45  # a bigger cluster gets one k+1 retry
SIL_MIN = 0.06  # p25 of `keepfold topics eval --splits`: 0.058 over 68 hand splits, 2026-11-15
MAX_DEPTH = 4  # no proposals for hubs this deep
RESTARTS, ITERS = 10, 30
LABEL_STOP = STOPWORDS | frozenset("about into using vs via not new".split())
PAGE_KINDS = ("resource", "note")
TOPIC_KINDS = (
    *PAGE_KINDS,
    "track",
    "concept",
)  # pages set_topics files (a course track, a concept)
CONV = ("Conversations", "Other conversations")
WATCHED = "Watched & searched"
TOP_RE = re.compile(r"^Topics: [^\r\n]*", re.MULTILINE)
TL_RE = re.compile(r"^Timeline: [^\r\n]*", re.MULTILINE)
DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
MONTH_RE = re.compile(r"^\d{4}-\d{2}-01$")
